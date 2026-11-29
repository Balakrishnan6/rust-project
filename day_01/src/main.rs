// // fn main() {
// //     let name = "Bala";
// //     let age = 22;
// //     println!("{}",name);
// //     println!("{}",age);
// // }

// fn main () {
//     let name = "Bala";
//     let mut age = 21;

//     //employee details
//     let salary: i32 = 18000;
//     let pf :f64 = 8.5;
//     let working:bool = true;
    
//     // lets age change using mutable variable 

//     age = 22;
//     println!("name:{}",name);
//     println!("age:{}",age);
//     println!("salary:{}",salary);
//     println!("pf:{}",pf);
//     println!("working:{}",working)
// }


// fn main(){
//     let name = "Bala";
//     let age = 25;

//     println!("name:{1},age:{0}",name,age);
// }
// fn main() {
//     let city = "Chennai";
//     let country = "India";

//     println!("{1} is in {0}", city, country);
// }


fn main(){
    let mut name = "Bala";
    let age:i32 = 22;
    let salary:f64 = 16000.5;

    name = "krishnan";

    println!("name:{2},age:{0},salary{1}",age,salary,name);
}